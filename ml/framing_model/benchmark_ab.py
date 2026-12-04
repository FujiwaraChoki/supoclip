"""Before/after A/B benchmark comparing heuristic framing vs. trained ONNX framing models.

Runs SupoClip's real ``build_vertical_filter_plan`` (and optional FFmpeg vertical
render) on held-out videos twice:
  - Baseline: ``FRAMING_MODEL=off`` (heuristic OpenCV + Tesseract pipeline)
  - Model:    ``FRAMING_MODEL=auto`` (with ``framing_scene_v1.onnx`` + ``framing_detector_v1.onnx``)

Produces a JSON summary report and side-by-side comparison contact sheets
(source + model overlay | baseline 9:16 | model 9:16).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Dict, List

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from src.media.ffmpeg import ffprobe_duration, ffprobe_video_size
from src.media.framing_model import open_framing_model
from src.media.reframing import (
    build_vertical_filter_plan,
    render_reframed_clip_ffmpeg,
)


def _prepare_excerpt(video_path: Path, out_dir: Path, max_seconds: float = 15.0) -> Path:
    excerpt = out_dir / f".excerpt_{video_path.stem}.mp4"
    if excerpt.is_file() and excerpt.stat().st_size > 10_000:
        return excerpt
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y", "-i", str(video_path),
            "-t", f"{max_seconds:.2f}", "-an",
            "-vf", "fps=30,scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", str(excerpt),
        ],
        check=True,
        timeout=120,
    )
    return excerpt


def _run_mode(video_path: Path, mode_env: str, out_mp4: Path | None, gaming_auto: bool) -> Dict[str, Any]:
    os.environ["FRAMING_MODEL"] = mode_env
    os.environ["GAMING_LAYOUT"] = "auto" if gaming_auto else "off"
    width, height = ffprobe_video_size(video_path)
    report: Dict[str, Any] = {}
    t0 = time.perf_counter()
    vfilter, fmode, caption_y = build_vertical_filter_plan(
        video_path, width, height, report=report
    )
    analysis_s = time.perf_counter() - t0
    rendered = None
    if out_mp4 is not None:
        ok, _, _ = render_reframed_clip_ffmpeg(
            video_path,
            out_mp4,
            "vertical",
            vertical_plan=(vfilter, fmode),
        )
        if ok and out_mp4.is_file():
            rendered = str(out_mp4)
    return {
        "mode": mode_env,
        "kind": report.get("kind"),
        "caption_y": caption_y,
        "hook_center_y": report.get("hook_center_y"),
        "analysis_seconds": round(analysis_s, 3),
        "framing_model": report.get("framing_model"),
        "foregrounds": report.get("foregrounds"),
        "rendered": rendered,
    }


def _make_comparison_sheet(
    source: Path,
    baseline_mp4: Path,
    model_mp4: Path,
    out_jpg: Path,
    base_res: Dict[str, Any],
    mod_res: Dict[str, Any],
) -> None:
    dur = min(ffprobe_duration(source), 15.0)
    cap_src = cv2.VideoCapture(str(source))
    cap_base = cv2.VideoCapture(str(baseline_mp4))
    cap_mod = cv2.VideoCapture(str(model_mp4))
    analyzer = open_framing_model()

    colors = {
        "primary_subject": (60, 230, 80),
        "facecam": (255, 190, 40),
        "hud_element": (255, 110, 230),
        "burned_text": (60, 80, 255),
        "content_region": (240, 220, 60),
        "visual_focus": (50, 180, 255),
    }

    rows = []
    for frac in (0.15, 0.50, 0.82):
        t = dur * frac
        cap_src.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        cap_base.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        cap_mod.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok_s, f_s = cap_src.read()
        ok_b, f_b = cap_base.read()
        ok_m, f_m = cap_mod.read()
        if not (ok_s and ok_b and ok_m):
            continue

        # Draw model boxes on source preview
        src_vis = cv2.resize(f_s, (480, 270))
        if analyzer is not None:
            ann = analyzer.analyze_frame(src_vis, run_detector=True)
            sh, sw = src_vis.shape[:2]
            for b in ann.boxes:
                c = colors.get(b.label, (200, 200, 200))
                p1, p2 = (int(b.x1 * sw), int(b.y1 * sh)), (int(b.x2 * sw), int(b.y2 * sh))
                cv2.rectangle(src_vis, p1, p2, c, 2)
                cv2.putText(src_vis, f"{b.label}:{b.score:.2f}", (p1[0] + 2, max(12, p1[1] + 12)), 0, 0.38, c, 1)
            cv2.line(src_vis, (int(ann.focus_x * sw), 0), (int(ann.focus_x * sw), sh), (0, 255, 255), 1)
            label_s = f"t={t:.1f}s | {ann.scene} ({ann.framing} fit={ann.fit_prob:.2f})"
        else:
            label_s = f"t={t:.1f}s source"

        base_vis = cv2.resize(f_b, (180, 320))
        mod_vis = cv2.resize(f_m, (180, 320))

        # Draw hook_center_y / caption_y indicators on rendered previews
        for vis, res in ((base_vis, base_res), (mod_vis, mod_res)):
            vh, vw = vis.shape[:2]
            hy = res.get("hook_center_y") if res.get("hook_center_y") is not None else 0.14
            cy = res.get("caption_y") if res.get("caption_y") is not None else 0.78
            cv2.line(vis, (0, int(hy * vh)), (vw, int(hy * vh)), (0, 220, 120), 1)
            cv2.line(vis, (0, int(cy * vh)), (vw, int(cy * vh)), (255, 160, 0), 1)

        row_canvas = np.full((355, 890, 3), 22, dtype=np.uint8)
        row_canvas[35:305, 10:490] = src_vis
        row_canvas[30:350, 505:685] = base_vis
        row_canvas[30:350, 700:880] = mod_vis

        cv2.putText(row_canvas, label_s, (10, 22), 0, 0.50, (240, 240, 240), 1, cv2.LINE_AA)
        cv2.putText(row_canvas, f"BASE: {base_res['kind']}", (505, 20), 0, 0.45, (180, 180, 255), 1, cv2.LINE_AA)
        cv2.putText(row_canvas, f"MODEL: {mod_res['kind']}", (700, 20), 0, 0.45, (120, 255, 160), 1, cv2.LINE_AA)
        rows.append(row_canvas)

    cap_src.release()
    cap_base.release()
    cap_mod.release()
    if rows:
        cv2.imwrite(str(out_jpg), cv2.vconcat(rows), [int(cv2.IMWRITE_JPEG_QUALITY), 90])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--videos", type=Path, nargs="+", required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--render", action="store_true")
    parser.add_argument("--gaming-auto", action="store_true")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    results: List[Dict[str, Any]] = []
    for vp in args.videos:
        if not vp.is_file():
            continue
        name = vp.stem
        print(f"Benchmarking {name}...", flush=True)
        excerpt = _prepare_excerpt(vp, args.out_dir, max_seconds=12.0)
        base_mp4 = args.out_dir / f"{name}_baseline.mp4" if args.render else None
        mod_mp4 = args.out_dir / f"{name}_model.mp4" if args.render else None
        base_res = _run_mode(excerpt, "off", base_mp4, args.gaming_auto)
        mod_res = _run_mode(excerpt, "auto", mod_mp4, args.gaming_auto)
        if args.render and base_res["rendered"] and mod_res["rendered"]:
            _make_comparison_sheet(excerpt, base_mp4, mod_mp4, args.out_dir / f"{name}_compare.jpg", base_res, mod_res)
        results.append({"name": name, "baseline": base_res, "model": mod_res})
        print(
            f"  BASE: kind={base_res['kind']} hook_y={base_res['hook_center_y']} cap_y={base_res['caption_y']} "
            f"({base_res['analysis_seconds']:.2f}s)\n"
            f"  MOD : kind={mod_res['kind']} hook_y={mod_res['hook_center_y']} cap_y={mod_res['caption_y']} "
            f"scene={(mod_res.get('framing_model') or {}).get('dominant_scene')} "
            f"({mod_res['analysis_seconds']:.2f}s)",
            flush=True,
        )

    (args.out_dir / "ab_report.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"Wrote {len(results)} A/B comparisons -> {args.out_dir / 'ab_report.json'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

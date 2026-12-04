"""Download a diverse public video corpus for training/evaluating framing models.

Uses ``yt-dlp`` to fetch short 720p video-only excerpts from varied public formats
(talking heads, multi-person podcasts/interviews, gaming with facecams & HUDs,
reaction streams, coding/slide/document screens, sports/B-roll, and subtitled
footage). Each category is tagged with a weak prior only for balanced sampling;
actual training labels come exclusively from teacher VLM grounding + QA.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Dict, List, Tuple

# (bucket_name, yt-dlp search query, desired video count)
CORPUS_QUERIES: List[Tuple[str, str, int]] = [
    # Talking heads & solo commentary
    ("talking_head_studio", "youtube commentary essay talking head camera 2025", 10),
    ("talking_head_webcam", "developer vlog desk setup talking to camera", 8),
    # Multi-person podcasts, interviews, panels, split calls
    ("podcast_two_shot", "podcast interview two people wide shot studio", 10),
    ("podcast_panel", "roundtable discussion panel interview 3 people", 8),
    ("street_interview", "street interview crowds people talking microphone", 8),
    ("video_call_split", "zoom podcast interview split screen two webcams", 8),
    # Gaming with facecam + HUDs (variety of genres & duo/keyed cams)
    ("gaming_fps", "valorant apex legends gameplay facecam highlights", 10),
    ("gaming_minecraft_fortnite", "minecraft fortnite streamer facecam highlights", 10),
    ("gaming_moba_rpg", "league of legends elden ring gameplay webcam stream", 8),
    ("gaming_duo_keyed", "co-op gameplay two streamers webcam green screen", 8),
    ("gaming_no_cam", "gameplay walkthrough hud subtitles no commentary", 6),
    # Reaction videos (PiP creator over video/tweets)
    ("reaction_video", "reacting to viral clips streamer reaction video", 10),
    ("reaction_commentary", "youtuber reacting to reddit memes tweets screen", 8),
    # Content / Fit (slides, docs, code, charts, quiz cards)
    ("content_coding", "python typescript coding tutorial vscode screen recording", 10),
    ("content_slides", "conference keynote talk presentation slides diagram", 10),
    ("content_charts", "stock chart analysis dashboard financial screen explanation", 8),
    ("content_quiz", "trivia quiz game questions on screen youtube", 6),
    # B-roll, action, sports, demos, cooking
    ("broll_sports", "basketball soccer highlights broadcast wide angle", 8),
    ("broll_cooking_demo", "cooking recipe overhead kitchen demonstration", 8),
    ("broll_product_tech", "tech product review b-roll close up desk shots", 8),
    # Burned-in stylized captions & multilingual subtitles
    ("subtitled_clips", "podcast clip burned in captions subtitles horizontal", 8),
    ("multilingual_subtitles", "japanese korean vlog english subtitles travel horizontal", 8),
]


def _search_entries(bucket: str, query: str, count: int) -> List[Dict[str, str]]:
    """Query YouTube metadata without downloading videos."""
    search_spec = f"ytsearch{count * 2}:{query}"
    cmd = [
        "yt-dlp",
        "--flat-playlist",
        "--dump-json",
        "--no-warnings",
        "--socket-timeout", "15",
        search_spec,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if res.returncode != 0:
        print(f"[warn] search failed for {bucket}: {res.stderr.strip()[:200]}", file=sys.stderr)
        return []
    entries: List[Dict[str, str]] = []
    for line in res.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        vid = item.get("id")
        duration = item.get("duration") or 0
        # Prefer 2 min to 90 min landscape-typical videos (skip Shorts < 70s & 10h livestreams)
        if not vid or (duration and (duration < 75 or duration > 7200)):
            continue
        entries.append(
            {
                "video_id": str(vid),
                "bucket": bucket,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "duration": float(duration) if duration else 0.0,
                "channel_id": str(item.get("channel_id") or item.get("uploader_id") or ""),
            }
        )
        if len(entries) >= count:
            break
    return entries


def _download_excerpt(entry: Dict[str, str], out_dir: Path, clip_seconds: int) -> Dict[str, str] | None:
    """Download a single 720p video-only excerpt from the middle of the video."""
    vid = entry["video_id"]
    bucket = entry["bucket"]
    target = out_dir / f"{bucket}__{vid}.mp4"
    if target.is_file() and target.stat().st_size > 100_000:
        return {**entry, "path": str(target)}

    dur = float(entry.get("duration") or 0.0)
    start = 60 if dur == 0 or dur > 180 else max(15, int(dur * 0.25))
    end = start + clip_seconds
    section = f"*{start}-{end}"

    tmp_template = str(out_dir / f".tmp_{bucket}__{vid}.%(ext)s")
    cmd = [
        "yt-dlp",
        "--no-playlist",
        "--no-warnings",
        "--quiet",
        "--socket-timeout", "20",
        "--retries", "2",
        "--download-sections", section,
        "--force-keyframes-at-cuts",
        "-f", "bv*[height<=720][height>=360][ext=mp4]/bv*[height<=720][height>=360]/b[height<=720]",
        "--merge-output-format", "mp4",
        "-o", tmp_template,
        entry["url"],
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:
        return None
    if res.returncode != 0:
        for leftover in out_dir.glob(f".tmp_{bucket}__{vid}.*"):
            leftover.unlink(missing_ok=True)
        return None

    candidates = sorted(out_dir.glob(f".tmp_{bucket}__{vid}.*"))
    if not candidates:
        return None
    src = candidates[0]
    if src.suffix.lower() != ".mp4":
        conv = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", str(target)],
            capture_output=True,
            timeout=120,
        )
        src.unlink(missing_ok=True)
        if conv.returncode != 0 or not target.is_file():
            return None
    else:
        src.rename(target)

    # Verify landscape/usable dimensions via ffprobe
    probe = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", str(target),
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if probe.returncode != 0 or "x" not in probe.stdout:
        target.unlink(missing_ok=True)
        return None
    try:
        w, h = (int(v) for v in probe.stdout.strip().splitlines()[0].split("x"))
    except ValueError:
        target.unlink(missing_ok=True)
        return None
    if w < 480 or h < 270 or w < h:
        # Keep landscape sources (16:9 / 4:3 / wide) that SupoClip reframes to 9:16
        target.unlink(missing_ok=True)
        return None
    return {**entry, "path": str(target), "width": w, "height": h}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--clip-seconds", type=int, default=75)
    parser.add_argument("--scale", type=float, default=1.0, help="Scale factor on per-bucket video counts")
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    all_entries: List[Dict[str, str]] = []
    seen_ids: set[str] = set()
    seen_channels: Dict[str, int] = {}

    print(f"Searching {len(CORPUS_QUERIES)} diverse categories...", flush=True)
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {
            pool.submit(_search_entries, bucket, query, max(2, int(round(count * args.scale)))): bucket
            for bucket, query, count in CORPUS_QUERIES
        }
        for fut in as_completed(futs):
            bucket = futs[fut]
            rows = fut.result()
            added = 0
            for row in rows:
                vid = row["video_id"]
                ch = row["channel_id"]
                # Cap per-channel videos at 2 so train/val/test have high creator diversity
                if vid in seen_ids or (ch and seen_channels.get(ch, 0) >= 2):
                    continue
                seen_ids.add(vid)
                if ch:
                    seen_channels[ch] = seen_channels.get(ch, 0) + 1
                all_entries.append(row)
                added += 1
            print(f"  [{bucket}] queued {added} videos", flush=True)

    print(f"Downloading {len(all_entries)} excerpts ({args.clip_seconds}s each) with {args.workers} workers...", flush=True)
    manifest: List[Dict[str, str]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(_download_excerpt, e, args.out_dir, args.clip_seconds): e for e in all_entries}
        done = 0
        for fut in as_completed(futs):
            done += 1
            result = fut.result()
            if result is not None:
                manifest.append(result)
            if done % 15 == 0 or done == len(futs):
                print(f"  progress: {done}/{len(futs)} attempted, {len(manifest)} downloaded ({time.time()-t0:.1f}s)", flush=True)

    manifest_path = args.out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Done! {len(manifest)} landscape videos saved -> {manifest_path}", flush=True)
    return 0 if manifest else 1


if __name__ == "__main__":
    raise SystemExit(main())

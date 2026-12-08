"""Collect an open, zero-bot-gate HD video corpus for framing model training.

Fetches Creative Commons / public-domain HD MP4 streams from open repositories
(media.ccc.de talks/demos/panels + Internet Archive open collections covering
screen demos, interviews, gaming, cooking, and sports) and trims short 45s
representative windows so framing datasets can be built reproducibly on any
cloud GPU without login or anti-bot gates.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import random
import subprocess
from typing import Any, Dict, List, Optional, Tuple
import urllib.parse
import urllib.request


def _fetch_json(url: str, timeout: int = 20) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "SupoClip-Research/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _discover_ccc(limit: int) -> List[Tuple[str, str, str]]:
    """Return list of (bucket, video_id, mp4_url) from media.ccc.de."""
    out: List[Tuple[str, str, str]] = []
    data = _fetch_json("https://api.media.ccc.de/public/events?limit=220")
    events = data.get("events", [])
    random.Random(42).shuffle(events)
    for ev in events:
        if len(out) >= limit:
            break
        if ev.get("original_language") not in ("eng", "deu", "eng-deu", None):
            continue
        title = (ev.get("title") or "").lower()
        guid = ev.get("guid") or ""
        if not guid:
            continue
        try:
            detail = _fetch_json(f"https://api.media.ccc.de/public/events/{guid}", timeout=12)
        except Exception:
            continue
        recs = detail.get("recordings") or []
        mp4 = next(
            (r for r in recs if r.get("mime_type") == "video/mp4" and r.get("high_quality") and r.get("recording_url")),
            None,
        ) or next(
            (r for r in recs if r.get("mime_type") == "video/mp4" and r.get("recording_url")),
            None,
        )
        if not mp4:
            continue
        if any(k in title for k in ("panel", "q&a", "interview", "fireside", "discussion")):
            bucket = "podcast_panel"
        elif any(k in title for k in ("code", "linux", "kernel", "rust", "python", "compiler", "hack", "exploit")):
            bucket = "content_coding"
        elif any(k in title for k in ("demo", "hardware", "robot", "diy", "workshop")):
            bucket = "broll_product_tech"
        else:
            bucket = "content_slides"
        out.append((bucket, f"ccc_{guid[:10]}", mp4["recording_url"]))
    return out


def _discover_archive(query: str, bucket: str, limit: int) -> List[Tuple[str, str, str]]:
    """Return list of (bucket, video_id, mp4_url) from archive.org open video collections."""
    params = urllib.parse.urlencode(
        {
            "q": f"({query}) AND mediatype:movies AND format:MPEG4",
            "fl[]": ["identifier", "title"],
            "rows": str(limit * 3),
            "page": "1",
            "output": "json",
        },
        doseq=True,
    )
    try:
        data = _fetch_json(f"https://archive.org/advancedsearch.php?{params}", timeout=20)
    except Exception:
        return []
    docs = data.get("response", {}).get("docs", [])
    out: List[Tuple[str, str, str]] = []
    for doc in docs:
        if len(out) >= limit:
            break
        ident = doc.get("identifier")
        if not ident:
            continue
        try:
            meta = _fetch_json(f"https://archive.org/metadata/{ident}/files", timeout=12)
        except Exception:
            continue
        files = meta.get("result") or []
        mp4s = [
            f
            for f in files
            if str(f.get("name", "")).lower().endswith(".mp4")
            and 2_000_000 <= int(f.get("size") or 0) <= 450_000_000
        ]
        if not mp4s:
            continue
        best = sorted(mp4s, key=lambda x: int(x.get("size") or 0))[0]
        url = f"https://archive.org/download/{ident}/{urllib.parse.quote(best['name'])}"
        safe_id = "".join(c if c.isalnum() or c in "_-" else "_" for c in ident)[:18]
        out.append((bucket, f"ia_{safe_id}", url))
    return out


def _fetch_clip(item: Tuple[str, str, str], out_dir: Path, duration: int = 45) -> Optional[Dict[str, Any]]:
    bucket, vid, url = item
    bdir = out_dir / bucket
    bdir.mkdir(parents=True, exist_ok=True)
    dst = bdir / f"{vid}.mp4"
    if dst.is_file() and dst.stat().st_size > 100_000:
        return {"bucket": bucket, "video_id": vid, "path": str(dst)}
    # Seek into the middle (60s or 15s) to skip title cards and capture active content
    for ss in ("60", "10", "0"):
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-ss", ss, "-i", url,
            "-t", str(duration),
            "-vf", "scale='min(960,iw)':-2",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
            "-an", str(dst),
        ]
        try:
            res = subprocess.run(cmd, timeout=45, capture_output=True)
            if res.returncode == 0 and dst.is_file() and dst.stat().st_size > 80_000:
                return {"bucket": bucket, "video_id": vid, "path": str(dst)}
        except Exception:
            pass
    if dst.is_file():
        dst.unlink(missing_ok=True)
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--ccc-count", type=int, default=45)
    parser.add_argument("--archive-per-bucket", type=int, default=12)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    items: List[Tuple[str, str, str]] = []
    print("Discovering open HD videos from media.ccc.de...", flush=True)
    items.extend(_discover_ccc(args.ccc_count))
    print(f"  CCC discovered: {len(items)}", flush=True)

    archive_queries = [
        ("gameplay OR speedrun OR minecraft OR esports OR gaming", "gaming_gameplay"),
        ("interview OR podcast OR conversation OR roundtable", "podcast_talking"),
        ("cooking OR recipe OR kitchen OR baking", "broll_cooking_demo"),
        ("sports OR basketball OR skateboarding OR cycling", "broll_sports"),
        ("tutorial OR programming OR presentation OR webinar", "content_tutorial"),
    ]
    for q, bkt in archive_queries:
        found = _discover_archive(q, bkt, args.archive_per_bucket)
        print(f"  Archive [{bkt}]: {len(found)}", flush=True)
        items.extend(found)

    print(f"Fetching {len(items)} 45s HD windows with {args.workers} workers...", flush=True)
    manifest: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = [pool.submit(_fetch_clip, it, args.out_dir) for it in items]
        for fut in as_completed(futs):
            row = fut.result()
            if row:
                manifest.append(row)
                if len(manifest) % 10 == 0:
                    print(f"  fetched {len(manifest)}/{len(items)}", flush=True)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Done! Saved {len(manifest)} videos -> {args.out_dir / 'manifest.json'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

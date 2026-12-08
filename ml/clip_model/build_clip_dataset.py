"""Build a real multimodal clip-editing dataset from open HD video talks/interviews/demos.

Pulls diverse English HD recordings from ``media.ccc.de`` (direct MP4 streams,
covering solo talks, multi-speaker panels, interviews, live coding/terminal
demos, slide decks, and Q&As — zero rate limits or anti-bot gates):
1. Streams a 75s mid-talk excerpt (video + 16kHz mono PCM audio) via ffmpeg.
2. Transcribes with word-level timestamps using ``faster-whisper`` (large-v3)
   via direct float32 numpy audio (no PyAV dependency issues).
3. Computes per-sentence audio RMS energy + extracts 4 visual keyframes per
   candidate clip matching SupoClip's ``review_clip_edges`` / ``rerank_candidates``
   format in ``backend/src/ai.py``.
4. Enforces strict video-level train / val / test splits (zero video overlap).
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import random
import re
import subprocess
import time
from typing import Any, Dict, List, Tuple
import urllib.request

import cv2
import numpy as np


def _fetch_json(url: str, timeout: int = 20) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "SupoClip-DatasetBuilder/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _discover_events(max_events: int) -> List[Dict[str, Any]]:
    """Fetch recent & popular English HD conference/interview/demo events from media.ccc.de."""
    urls = [
        "https://api.media.ccc.de/public/events/recent",
        "https://api.media.ccc.de/public/events/popular?year=2025",
        "https://api.media.ccc.de/public/events/popular?year=2024",
    ]
    seen: set[str] = set()
    raw_events: List[Dict[str, Any]] = []
    for u in urls:
        try:
            data = _fetch_json(u)
            for ev in data.get("events", []):
                guid = str(ev.get("guid") or "")
                lang = str(ev.get("original_language") or "")
                dur = float(ev.get("length") or 0)
                if not guid or guid in seen or "eng" not in lang or dur < 300:
                    continue
                seen.add(guid)
                raw_events.append(ev)
        except Exception as exc:
            print(f"[warn] failed {u}: {exc}", flush=True)

    resolved: List[Dict[str, Any]] = []

    def resolve_one(ev: Dict[str, Any]) -> Dict[str, Any] | None:
        try:
            detail = _fetch_json(ev["url"], timeout=15)
        except Exception:
            return None
        recs = [
            r for r in detail.get("recordings", [])
            if r.get("mime_type") == "video/mp4"
            and "eng" in str(r.get("language") or "")
            and r.get("recording_url")
            and int(r.get("height") or 0) >= 480
        ]
        if not recs:
            return None
        # Prefer ~720p HD mp4 (fast stream, crisp slides & faces)
        recs.sort(key=lambda r: abs(int(r.get("height") or 720) - 720))
        best = recs[0]
        return {
            "video_id": str(ev["guid"]),
            "title": str(ev.get("title") or ""),
            "subtitle": str(ev.get("subtitle") or ""),
            "duration": float(ev.get("length") or 600),
            "mp4_url": str(best["recording_url"]),
            "conference": str(ev.get("conference_title") or "talk"),
        }

    with ThreadPoolExecutor(max_workers=10) as pool:
        futs = [pool.submit(resolve_one, ev) for ev in raw_events[: max_events * 2]]
        for fut in as_completed(futs):
            row = fut.result()
            if row is not None:
                resolved.append(row)
                if len(resolved) >= max_events:
                    break
    return resolved


def _fetch_excerpt(ev: Dict[str, Any], media_dir: Path, clip_seconds: int) -> Tuple[Dict[str, Any], Path, Path] | None:
    vid = re.sub(r"[^A-Za-z0-9_-]", "", ev["video_id"])[:24]
    mp4_path = media_dir / f"{vid}.mp4"
    wav_path = media_dir / f"{vid}.wav"
    if mp4_path.is_file() and wav_path.is_file() and mp4_path.stat().st_size > 100_000:
        return ev, mp4_path, wav_path

    dur = float(ev.get("duration") or 600.0)
    # Grab 75s from 25%-45% into the talk (past intro music/housekeeping)
    start = int(max(90, min(dur - clip_seconds - 30, dur * 0.30)))
    cmd = [
        "ffmpeg", "-v", "error", "-y",
        "-ss", str(start),
        "-i", ev["mp4_url"],
        "-t", str(clip_seconds),
        "-vf", "scale=640:-2:flags=area,fps=10",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-an", str(mp4_path),
        "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", str(wav_path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=75)
    except subprocess.TimeoutExpired:
        mp4_path.unlink(missing_ok=True)
        wav_path.unlink(missing_ok=True)
        return None
    if res.returncode != 0 or not mp4_path.is_file() or not wav_path.is_file():
        mp4_path.unlink(missing_ok=True)
        wav_path.unlink(missing_ok=True)
        return None
    return ev, mp4_path, wav_path


def _load_wav_float32(wav_path: Path) -> np.ndarray:
    cmd = ["ffmpeg", "-v", "error", "-i", str(wav_path), "-f", "f32le", "-ac", "1", "-ar", "16000", "-"]
    res = subprocess.run(cmd, capture_output=True, timeout=20)
    if res.returncode != 0 or not res.stdout:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(res.stdout, dtype=np.float32).copy()


def _audio_rms_by_second(audio: np.ndarray) -> List[float]:
    sr = 16000
    n_sec = max(1, len(audio) // sr)
    rms = [float(np.sqrt(np.mean(audio[s * sr : (s + 1) * sr] ** 2) + 1e-12)) for s in range(n_sec)]
    peak = max(max(rms), 1e-5)
    return [round(v / peak, 3) for v in rms]


def _segments_to_sentences(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    sentences: List[Dict[str, Any]] = []
    buf: List[Dict[str, Any]] = []

    def flush():
        nonlocal buf
        if not buf:
            return
        text = " ".join(w["word"].strip() for w in buf).strip()
        text = re.sub(r"\s+([.,!?])", r"\1", text)
        if text:
            sentences.append(
                {
                    "id": len(sentences) + 1,
                    "start": round(float(buf[0]["start"]), 2),
                    "end": round(float(buf[-1]["end"]), 2),
                    "text": text,
                }
            )
        buf = []

    for seg in segments:
        words = seg.get("words") or []
        if not words:
            txt = str(seg.get("text", "")).strip()
            if txt:
                sentences.append({"id": len(sentences) + 1, "start": round(float(seg["start"]), 2), "end": round(float(seg["end"]), 2), "text": txt})
            continue
        for w in words:
            if buf and (float(w["start"]) - float(buf[-1]["end"])) > 1.1:
                flush()
            buf.append(w)
            if re.search(r"[.!?][\"')\]]*$", str(w["word"]).strip()) and len(buf) >= 3:
                flush()
            elif len(buf) >= 22:
                flush()
    flush()
    return sentences


def _extract_keyframes(video_path: Path, times: List[float], out_dir: Path, prefix: str) -> List[str]:
    cap = cv2.VideoCapture(str(video_path))
    paths: List[str] = []
    for idx, t in enumerate(times):
        cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, t) * 1000.0)
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        h, w = frame.shape[:2]
        tw = 448
        th = max(28, int(round(h * (tw / w))) // 28 * 28)
        resized = cv2.resize(frame, (tw, th), interpolation=cv2.INTER_AREA)
        out_p = out_dir / f"{prefix}_kf{idx}.jpg"
        cv2.imwrite(str(out_p), resized, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        paths.append(str(out_p))
    cap.release()
    return paths


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--max-videos", type=int, default=80)
    parser.add_argument("--clip-seconds", type=int, default=75)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    media_dir = args.out_dir / "media"
    kf_dir = args.out_dir / "keyframes"
    media_dir.mkdir(parents=True, exist_ok=True)
    kf_dir.mkdir(parents=True, exist_ok=True)

    print(f"Discovering up to {args.max_videos} English HD talks/demos/interviews from media.ccc.de...", flush=True)
    events = _discover_events(args.max_videos)
    print(f"Resolved {len(events)} direct MP4 streams. Streaming {args.clip_seconds}s excerpts...", flush=True)

    t0 = time.time()
    ready: List[Tuple[Dict[str, Any], Path, Path]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = [pool.submit(_fetch_excerpt, ev, media_dir, args.clip_seconds) for ev in events]
        for i, fut in enumerate(as_completed(futs), 1):
            res = fut.result()
            if res is not None:
                ready.append(res)
            if i % 10 == 0 or i == len(futs):
                print(f"  fetched {i}/{len(futs)}, ready={len(ready)} ({time.time()-t0:.1f}s)", flush=True)

    # Video-level stratified split: 76% train / 12% val / 12% test
    rng = random.Random(args.seed)
    vids = [ev["video_id"] for ev, _, _ in ready]
    rng.shuffle(vids)
    n_test = max(6, int(round(len(vids) * 0.12)))
    n_val = max(6, int(round(len(vids) * 0.12)))
    split_map = {}
    for idx, vid in enumerate(vids):
        if idx < n_test:
            split_map[vid] = "test"
        elif idx < n_test + n_val:
            split_map[vid] = "val"
        else:
            split_map[vid] = "train"

    print(f"Transcribing {len(ready)} clips with faster-whisper large-v3 on GPU...", flush=True)
    from faster_whisper import WhisperModel
    whisper = WhisperModel("large-v3", device="cuda", compute_type="float16")

    candidates: List[Dict[str, Any]] = []
    for idx, (ev, mp4_path, wav_path) in enumerate(ready, 1):
        audio = _load_wav_float32(wav_path)
        if audio.size < 16000 * 10:
            continue
        try:
            segs_iter, info = whisper.transcribe(audio, language="en", word_timestamps=True, vad_filter=True)
            segs = [
                {
                    "start": s.start,
                    "end": s.end,
                    "text": s.text,
                    "words": [{"word": w.word, "start": w.start, "end": w.end} for w in (s.words or [])],
                }
                for s in segs_iter
            ]
        except Exception as exc:
            print(f"  [warn] whisper failed on {ev['video_id']}: {exc}", flush=True)
            continue

        sentences = _segments_to_sentences(segs)
        if len(sentences) < 7:
            continue
        rms = _audio_rms_by_second(audio)
        for s in sentences:
            s0 = max(0, int(s["start"]))
            s1 = min(len(rms), max(s0 + 1, int(np.ceil(s["end"]))))
            s["energy"] = round(float(np.mean(rms[s0:s1])), 2) if rms[s0:s1] else 0.5

        n = len(sentences)
        # Generate 3 realistic candidate windows per talk (including intentionally slightly
        # mis-aligned opening/closing edges so the model learns real boundary repair!)
        spans = []
        if n >= 12:
            spans.append((2, min(n - 3, 2 + rng.randint(4, 6))))
            m = n // 2
            spans.append((max(3, m - 2), min(n - 3, m + rng.randint(2, 5))))
            spans.append((max(4, n - 8), min(n - 2, n - 2)))
        else:
            spans.append((2, n - 2))

        vid_slug = re.sub(r"[^A-Za-z0-9_-]", "", ev["video_id"])[:20]
        for c_i, (a, b) in enumerate(spans):
            if b <= a + 1:
                continue
            first_id = sentences[a]["id"]
            last_id = sentences[b]["id"]
            open_slice = sentences[max(0, a - 3) : min(n, a + 4)]
            close_slice = sentences[max(0, b - 3) : min(n, b + 4)]
            clip_sents = sentences[a : b + 1]
            t_start = clip_sents[0]["start"]
            t_end = clip_sents[-1]["end"]
            if (t_end - t_start) < 9.0:
                continue

            kf_times = [round(t_start + (t_end - t_start) * f, 2) for f in (0.08, 0.35, 0.65, 0.92)]
            cand_id = f"ccc__{vid_slug}__c{c_i}"
            kf_paths = _extract_keyframes(mp4_path, kf_times, kf_dir, cand_id)
            if len(kf_paths) < 3:
                continue

            candidates.append(
                {
                    "candidate_id": cand_id,
                    "video_id": ev["video_id"],
                    "source_title": ev["title"],
                    "conference": ev["conference"],
                    "split": split_map[ev["video_id"]],
                    "start": t_start,
                    "end": t_end,
                    "first_id": first_id,
                    "last_id": last_id,
                    "opening": [{**s, "in_clip": first_id <= s["id"] <= last_id} for s in open_slice],
                    "closing": [{**s, "in_clip": first_id <= s["id"] <= last_id} for s in close_slice],
                    "clip_text": " ".join(s["text"] for s in clip_sents),
                    "keyframe_times": kf_times[: len(kf_paths)],
                    "keyframes": [str(Path(p).relative_to(args.out_dir)) for p in kf_paths],
                    "mean_energy": round(float(np.mean([s["energy"] for s in clip_sents])), 2),
                    "peak_energy": round(float(np.max([s["energy"] for s in clip_sents])), 2),
                }
            )
        if idx % 10 == 0 or idx == len(ready):
            print(f"  transcribed {idx}/{len(ready)} -> {len(candidates)} multimodal clip candidates", flush=True)

    out_jsonl = args.out_dir / "clip_candidates.jsonl"
    with out_jsonl.open("w", encoding="utf-8") as fh:
        for c in candidates:
            fh.write(json.dumps(c) + "\n")
    counts: Dict[str, int] = {}
    for c in candidates:
        counts[c["split"]] = counts.get(c["split"], 0) + 1
    print(f"Done! {len(candidates)} multimodal clip candidates -> {counts} ({out_jsonl})", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

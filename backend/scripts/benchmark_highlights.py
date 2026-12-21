"""Offline benchmark and profile learning. Run from backend with python -m scripts.benchmark_highlights."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import secrets
import subprocess
import tempfile

from scripts.compare_highlights import make_ballot
from src.edit_preferences import learn_profile

ARMS = ("OpusClip", "Human")
CRITERIA = ("opening", "story", "publish")


def _fingerprint(path: Path) -> str:
    # Hash the video stream so remuxing or changing metadata cannot inflate coverage.
    result = subprocess.run([
        "ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:V:0",
        "-c", "copy", "-f", "hash", "-",
    ], capture_output=True, timeout=60, check=True, text=True)
    digest = result.stdout.strip().removeprefix("SHA256=")
    if not re.fullmatch("[0-9a-f]{64}", digest) or digest == hashlib.sha256(b"").hexdigest():
        raise ValueError("Missing video stream.")
    return digest


def prepare(roots: list[Path], output: Path, limit: int = 60) -> int:
    """Use exactly the same distinct source set in both head-to-head reviews."""
    if output.exists() or limit < 50 or len({p.resolve() for p in roots}) != 3:
        raise ValueError("Use three distinct directories, a fresh output folder and a limit of at least 50.")
    pools = [{p.relative_to(root) for p in root.rglob("*.mp4") if p.is_file()} for root in roots]
    matched = sorted(set.intersection(*pools))
    if len(matched) < 50:
        raise ValueError(f"Only {len(matched)} matched sources. At least 50 are required.")
    secrets.SystemRandom().shuffle(matched)
    sample = matched[:limit]
    fingerprints = set()
    for name in sample:
        for root in roots:
            digest = _fingerprint(root / name)
            if digest in fingerprints:
                raise ValueError("Repeated video stream. Check source identities and export folders.")
            fingerprints.add(digest)
    manifest = {"matched": len(matched), "available": [len(pool) for pool in pools],
                "sources": [str(name) for name in sample], "keys": {}}
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        folder = Path(tmp)
        for i, arm in enumerate(ARMS, 1):
            dest = folder / f"review-{i}"
            count = make_ballot(roots[0], roots[i], dest, ("SupoClip", arm), limit, selection=sample)
            if count != len(sample):
                raise ValueError("Input changed during preparation.")
            page = (dest / "index.html").read_text()
            manifest["keys"][arm] = json.loads(re.search(r"const ballot=(.*)", page)[1])["key"]
        (folder / "private.json").write_text(json.dumps(manifest, indent=2))
        folder.rename(output)
    return len(sample)


def _votes(path: Path, key: str, count: int, labels: list[str]) -> list:
    data = json.loads(path.read_text())
    rows = data.get("votes")
    if data.get("key") != key or not isinstance(rows, list) or len(rows) != count:
        raise ValueError("Wrong ballot or incomplete review.")
    if any(not isinstance(row, list) or len(row) != 3 or any(v not in [*labels, "Tie"] for v in row)
           for row in rows):
        raise ValueError("Invalid vote.")
    return rows


def _summary(choices: tuple[str, ...]) -> dict:
    wins, ties = choices.count("SupoClip"), choices.count("Tie")
    n = len(choices) - ties
    result = {"wins": wins, "ties": ties, "losses": n - wins, "decisive_win_rate": None, "wilson95": None}
    if n:
        p, z = wins / n, 1.96
        center = (wins + z*z/2) / (n + z*z)
        width = z * math.sqrt(n*p*(1-p) + z*z/4) / (n + z*z)
        result.update(decisive_win_rate=round(p, 4), wilson95=[round(center-width, 4), round(center+width, 4)])
    return result


def score(folder: Path, ballots: list[Path]) -> dict:
    meta = json.loads((folder / "private.json").read_text())
    n = len(meta["sources"])
    if len(set(meta["sources"])) != n or n < 50 or len(ballots) != len(ARMS):
        raise ValueError("Expected two reviews of at least 50 distinct sources.")
    result = {"sources": n, "matched": meta["matched"], "available": meta["available"]}
    for arm, file in zip(ARMS, ballots):
        rows = _votes(file, meta["keys"][arm], n, ["SupoClip", arm])
        result[arm] = dict(zip(CRITERIA, map(_summary, zip(*rows))))
    return result


def train(folder: Path, ballot: Path) -> dict:
    meta = json.loads((folder / "features.json").read_text())
    rows = _votes(ballot, meta["key"], len(meta["pairs"]), meta["labels"])
    preferences = learn_profile(meta["labels"], meta["pairs"], rows)
    if not preferences:
        raise ValueError("The reviewed differences did not show a preference.")
    return {"version": 1, "preferences": preferences}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    build = commands.add_parser("prepare")
    build.add_argument("roots", type=Path, nargs=3, help="SupoClip, OpusClip, human export directories in order")
    build.add_argument("folder", type=Path)
    build.add_argument("--limit", type=int, default=60)
    report = commands.add_parser("score")
    report.add_argument("folder", type=Path)
    report.add_argument("votes", type=Path, nargs=2)
    profile = commands.add_parser("train")
    profile.add_argument("folder", type=Path)
    profile.add_argument("votes", type=Path)
    args = parser.parse_args()
    if args.action == "prepare":
        print(f"Prepared two reviews of {prepare(args.roots, args.folder, args.limit)} sources each.")
    else:
        print(json.dumps((train if args.action == "train" else score)(args.folder, args.votes), indent=2))

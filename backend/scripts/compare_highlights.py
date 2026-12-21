"""Make an offline, randomized A/B ballot from matched MP4 exports.

Run with two directories containing the same relative filenames, one clip per
source. Give each reviewer a fresh output folder. No web server is required.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import secrets
import shutil
import tempfile


def make_ballot(left: Path, right: Path, output: Path, labels: tuple[str, str], limit: int = 50,
                *, selection: list[Path] | None = None, features: bool = False) -> int:
    if limit < 1 or left.resolve() == right.resolve() or labels[0] == labels[1] or "Tie" in labels:
        raise ValueError("Use a positive limit and two distinct sources and labels.")
    if output.exists():
        raise FileExistsError("Choose a new directory for this ballot.")
    files = sorted(left.rglob("*.mp4")) if selection is None else [left / name for name in selection]
    pairs = [
        (p, right / p.relative_to(left)) for p in files
        if p.is_file() and (right / p.relative_to(left)).is_file()
    ]
    if not pairs:
        raise ValueError("No matching relative MP4 filenames.")
    rng = secrets.SystemRandom()
    rng.shuffle(pairs)
    pairs = pairs[:limit]
    # Balance A/B positions, with a random extra side for an odd sample.
    sides = [i % 2 for i in range(len(pairs))]
    if rng.randrange(2):
        sides = [1 - s for s in sides]
    rng.shuffle(sides)
    key = secrets.token_hex(12)
    payload = json.dumps({"labels": labels, "sides": sides, "key": key})
    page = Path(__file__).with_name("compare_highlights.html").read_text()
    # The labels may come from the command line. Keep them out of markup.
    page = page.replace("__BALLOT__", payload.replace("<", "\\u003c"))
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        folder = Path(tmp)
        for number, (pair, side) in enumerate(zip(pairs, sides)):
            for pos, name in enumerate("AB"):
                shutil.copyfile(pair[side ^ pos], folder / f"{number}-{name}.mp4")
        if features:
            from src.edit_preferences import differences

            rows = [differences(*(json.loads(p.with_suffix(".review.json").read_text()) for p in pair))
                    for pair in pairs]
            (folder / "features.json").write_text(json.dumps({"key": key, "labels": labels, "pairs": rows}))
        (folder / "index.html").write_text(page)
        folder.rename(output)
    return len(pairs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("left", "right", "output"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--labels", nargs=2, default=["Previous", "Current"])
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--features", action="store_true", help="Use matched .review.json sidecars")
    args = parser.parse_args()
    count = make_ballot(args.left, args.right, args.output, tuple(args.labels), args.limit, features=args.features)
    print(f"Prepared {count} matched pairs. Open index.html in the new folder.")

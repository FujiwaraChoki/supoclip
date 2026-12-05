"""Summarize local JSON pipeline logs without exporting identifiers or messages."""
import argparse
from collections import defaultdict, Counter
import json
import math
import statistics
import sys


def summarize(lines):
    timings = defaultdict(list)
    outcomes = defaultdict(Counter)
    allowed = {"download", "prepare_source", "transcription", "highlight_analysis",
               "workflow_plan", "highlight_selection", "render_batch", "render_clip",
               "job_attempt", "ffmpeg_command", "ffprobe_command", "media_command"}
    for line in lines:
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                continue
            name = row.get("pipeline_stage")
            value = row.get("pipeline_elapsed_ms")
            outcome = row.get("pipeline_outcome")
            if not isinstance(name, str) or name not in allowed:
                continue
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                continue
            if outcome not in ("returned", "exception", "cancelled", "nonzero_exit"):
                continue
            timings[name].append(value)
            outcomes[name][outcome] += 1
        except (ValueError, TypeError):
            continue
    return {name: {"count": len(values), "median_ms": statistics.median(values),
                   "p95_ms": sorted(values)[math.ceil(.95 * len(values)) - 1],
                   "outcomes": dict(outcomes[name])}
            for name, values in sorted(timings.items())}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", nargs="?", help="JSON lines file; defaults to stdin")
    args = parser.parse_args()
    if args.log:
        with open(args.log, encoding="utf-8") as handle:
            result = summarize(handle)
    else:
        result = summarize(sys.stdin)
    print(json.dumps(result, indent=2))

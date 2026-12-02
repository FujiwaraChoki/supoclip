"""Score cuts that already exist, from their subtitles.

    python -m longcut.evaluate OUTPUT_FOLDER [--force] [--llm provider:model]

OUTPUT_FOLDER holds a ``plan.json`` and the ``cut_NN.srt`` files LongCut wrote. Each cut without a score
(every cut with ``--force``) gets the same 0-100 evaluation new cuts get while planning: hook, retention,
value and standalone, 0-25 each, and a verdict. The .srt is the cut as the viewer hears it, so neither the
source video nor its transcript is needed. Scores are written back into ``plan.json``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
from pathlib import Path
from typing import Any, Optional

from .plan import SCORE_PART_MAX, SCORE_PARTS, ScoreOut

log = logging.getLogger("longcut.evaluate")

_TIME = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{3})\s*-->")
# Long cuts are 20 minutes at most; this keeps a very dense one inside any model's context.
MAX_TRANSCRIPT_CHARS = 60_000


def srt_lines(text: str) -> list[tuple[float, str]]:
    """(start seconds, text) per cue."""
    cues: list[tuple[float, str]] = []
    for block in re.split(r"\r?\n\s*\r?\n", text.strip()):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        for index, line in enumerate(lines):
            match = _TIME.match(line)
            if match:
                h, m, s, ms = (int(g) for g in match.groups())
                words = " ".join(lines[index + 1 :])
                if words:
                    cues.append((h * 3600 + m * 60 + s + ms / 1000, words))
                break
    return cues


def _clock(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def transcript_text(cues: list[tuple[float, str]]) -> str:
    """Cue text grouped into lines that each start with a timestamp, about every 20 seconds."""
    lines: list[str] = []
    current: list[str] = []
    started = 0.0
    for at, text in cues:
        if current and at - started >= 20:
            lines.append(f"[{_clock(started)}] {' '.join(current)}")
            current = []
        if not current:
            started = at
        current.append(text)
    if current:
        lines.append(f"[{_clock(started)}] {' '.join(current)}")
    out = "\n".join(lines)
    return out if len(out) <= MAX_TRANSCRIPT_CHARS else out[:MAX_TRANSCRIPT_CHARS] + "\n[...]"


def system_prompt() -> str:
    from .planner import SCORE_RUBRIC

    rubric = SCORE_RUBRIC.replace("- score: evaluate each cut", "Evaluate the cut").replace(
        "in the same language as the titles", "in the same language as the transcript"
    )
    return (
        "You are a senior long-form video editor. You get the full transcript of one cut that will be published "
        "as a standalone 16:9 YouTube video, with its title. Judge it as a viewer who has not seen the rest of "
        "the original video would experience it. Lines start with the time inside the cut.\n\n"
        + rubric
        + "Stay content-neutral: never score down just because a topic is sensitive."
    )


def user_prompt(cut: dict[str, Any], transcript: str) -> str:
    minutes = (cut.get("duration_seconds") or 0) / 60
    return f"Title: {cut.get('title', '')}\nLength: {minutes:.1f} min\n\nTranscript:\n{transcript}"


def score_dict(score: ScoreOut) -> dict[str, Any]:
    parts = {part: max(0, min(SCORE_PART_MAX, int(getattr(score, part)))) for part in SCORE_PARTS}
    return {"total": sum(parts.values()), **parts, "verdict": " ".join(score.verdict.split())}


async def evaluate_folder(folder: Path, *, force: bool = False, model_name: Optional[str] = None) -> int:
    """Score the cuts in ``folder``; returns how many were scored."""
    plan_path = folder / "plan.json"
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    cuts = plan.get("cuts") or []
    todo = [cut for cut in cuts if force or not cut.get("score")]
    if not todo:
        log.info("Every cut already has a score.")
        return 0

    from .planner import make_agent

    agent = make_agent(ScoreOut, system_prompt(), model_name)
    scored = 0
    for position, cut in enumerate(todo, 1):
        number = cut.get("number", position)
        log.info("[%d/%d] Evaluating cut %s: %s", position, len(todo), number, cut.get("title", ""))
        srt_name = (cut.get("files") or {}).get("subtitles") or f"cut_{int(number):02d}.srt"
        srt = folder / srt_name
        if not srt.is_file():
            log.info("   skipped: %s not found", srt_name)
            continue
        cues = srt_lines(srt.read_text(encoding="utf-8", errors="replace"))
        if not cues:
            log.info("   skipped: %s has no text", srt_name)
            continue
        result = await agent.run(user_prompt(cut, transcript_text(cues)))
        cut["score"] = score_dict(result.output)
        scored += 1
        log.info("   score %d/100: %s", cut["score"]["total"], cut["score"]["verdict"])
        # Written after every cut so a stop halfway keeps what was done.
        tmp = plan_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(plan_path)
    log.info("Output: %s", folder)
    return scored


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="longcut.evaluate", description="Score existing LongCut cuts from their .srt.")
    parser.add_argument("folder", help="folder with plan.json and the cut_NN.srt files")
    parser.add_argument("--force", action="store_true", help="score cuts that already have a score again")
    parser.add_argument("--llm", default=None, help="model override, provider:model")
    args = parser.parse_args(argv)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False

    folder = Path(args.folder)
    if not (folder / "plan.json").is_file():
        print(f"No plan.json in {folder}", file=sys.stderr)
        return 2
    try:
        asyncio.run(evaluate_folder(folder, force=args.force, model_name=args.llm))
    except KeyboardInterrupt:
        return 130
    except Exception as error:  # noqa: BLE001 - one readable line for model/provider failures
        if type(error).__name__ in {"ModelHTTPError", "UnexpectedModelBehavior", "ModelAPIError"}:
            print(f"The model call failed: {str(error)[:300]}", file=sys.stderr)
            return 3
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
